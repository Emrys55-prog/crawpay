import { api, button, can, el, form, state } from "./core.js?v=d3-3";
import { account, audit, organization, organizations, overview, platformHome, requests, roles, users } from "./admin.js?v=d3-3";
import { client, clients, payment, payments } from "./work.js?v=d3-3";
import { attention, updateAttentionCount } from "./attention.js?v=d3-3";
import { takings } from "./takings.js?v=d4-1";
import { clientReport } from "./client-report.js?v=d4-2";

const view = document.getElementById("view");
const root = document.getElementById("app");
const channel = new BroadcastChannel("session");
let timer = null;

function show(...nodes) { view.replaceChildren(...nodes.filter(Boolean)); }

function restoreEnvironment() {
  const environment = document.querySelector(".environment-corner");
  const siteLink = document.querySelector(".auth-footer .env-link, .workspace-menu .env-link");
  if (environment && siteLink) environment.append(siteLink);
  environment?.querySelector(".status-dot")?.remove();
  if (environment && environment.parentElement !== document.body) document.body.prepend(environment);
}

function attachAuthEnvironment(heading, footer) {
  const environment = document.querySelector(".environment-corner");
  if (!environment) return;
  const badge = environment.querySelector(".env");
  badge.prepend(el("span", { class: "status-dot", "aria-hidden": "true" }));
  const siteLink = environment.querySelector(".env-link");
  if (siteLink && footer) footer.append(siteLink);
  heading.append(environment);
}

function authShow(...nodes) {
  restoreEnvironment();
  if (state.me) {
    view.className = "dashboard-view";
    show(...nodes);
    return;
  }
  view.className = "auth-layout";
  show(el("aside", { class: "auth-art", "aria-label": "CrawPay" },
    el("span", { class: "auth-brand" }, "CrawPay"),
    el("img", { class: "pillar-logo", src: "/assets/crawpay-pillar.svg?v=d1-3", alt: "CrawPay pillar illuminated by a lamp" })),
  el("section", { class: "auth-card" }, nodes));
}

function signedOut(message = "") {
  restoreEnvironment();
  clearInterval(timer);
  clearInterval(healthTimer);
  state.me = state.csrf = null;
  document.querySelectorAll("dialog").forEach((d) => d.close());
  root.className = "";
  root.querySelectorAll(".dashboard-header, .sidebar, .mobile-nav, #banner").forEach((n) => n.remove());
  signIn(message);
}
state.onSignedOut = () => { if (state.me) signedOut("You were signed out. Sign in again."); };
channel.onmessage = () => { if (state.me) signedOut("You signed out in another tab."); };
// A page restored by the Back button must not show what was on it before.
window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

function recoverAccount(trigger) {
  const dialog = el("dialog", { class: "recovery-dialog", "aria-labelledby": "recovery-title" });
  const close = () => dialog.close();
  const closeButton = el("button", { type: "button", class: "recovery-close", "aria-label": "Close recovery dialog", onclick: close }, "×");
  const content = el("div", { class: "recovery-content" });
  const heading = el("h2", { id: "recovery-title", tabindex: "-1" }, "Recover your account");
  const subtitle = el("p", { class: "recovery-subtitle" }, "Enter your workspace email to request account recovery.");
  const email = el("input", { id: "recovery-email", name: "email", type: "email", required: true,
    autocomplete: "email", placeholder: "you@company.com" });
  const error = el("p", { class: "recovery-error", role: "alert" });
  const submit = el("button", { type: "submit", class: "recovery-submit" }, "Send recovery email");
  const back = el("button", { type: "button", class: "auth-link recovery-back", onclick: close }, "← Back to login");
  const request = el("form", { onsubmit: async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    submit.textContent = "Sending...";
    error.textContent = "";
    const address = email.value.trim();
    try {
      await api("POST", "/auth/recovery-request", { email: address });
      if (!dialog.isConnected) return;
      const title = el("h2", { id: "recovery-title", tabindex: "-1" }, "Check your inbox");
      const feedback = el("p", { class: "recovery-subtitle", role: "status" },
        "If this account is eligible, we’ll email a link to confirm your recovery request.");
      const resend = el("button", { type: "button", class: "auth-link", onclick: async () => {
        if (resend.disabled) return;
        resend.disabled = true;
        try {
          await api("POST", "/auth/recovery-request", { email: address });
          feedback.textContent = "If this account is eligible, another confirmation email has been requested.";
        } catch (failure) {
          feedback.textContent = failure.message;
        } finally { resend.disabled = false; }
      } }, "Resend email");
      content.replaceChildren(el("div", { class: "recovery-success-mark", "aria-hidden": "true" },
        el("span", { class: "icon icon-check" })), title, feedback, resend,
      el("div", {}, el("button", { type: "button", class: "auth-link recovery-back", onclick: close }, "← Back to login")));
      title.focus();
    } catch (failure) {
      error.textContent = failure.message;
    } finally {
      submit.disabled = false;
      submit.textContent = "Send recovery email";
    }
  } }, el("label", { htmlFor: "recovery-email" }, "Email address"),
  el("div", { class: "auth-input" }, el("span", { class: "icon icon-mail", "aria-hidden": "true" }), email),
  error, submit, back);
  content.append(heading, subtitle, request);
  dialog.append(closeButton, el("div", { class: "recovery-mark", "aria-hidden": "true" },
    el("img", { src: "/assets/crawpay-mark.svg", alt: "" })), content);
  dialog.addEventListener("close", () => { dialog.remove(); if (trigger.isConnected) trigger.focus(); });
  document.body.append(dialog);
  dialog.showModal();
  email.focus();
}

function signIn(message) {
  const login = form([{ name: "email", label: "Email address", type: "email", required: true, autocomplete: "username" },
    { name: "password", label: "Password", type: "password", required: true }], "Sign in", async (v) => {
      const submit = login.querySelector('button[type="submit"]');
      submit.classList.add("is-loading");
      submit.textContent = "Signing in...";
      try {
        const data = await api("POST", "/auth/login", v);
        state.csrf = data.csrf_token;
        await start();
      } finally {
        submit.classList.remove("is-loading");
        submit.textContent = "Sign in";
      }
    });
  login.className = "login-form";
  const recover = el("button", { type: "button", class: "auth-link", onclick: () => recoverAccount(recover) }, "Forgot password?");
  for (const label of [...login.querySelectorAll("label")]) {
    const control = label.querySelector("input");
    const password = control.name === "password";
    control.id = "login-" + control.name;
    control.placeholder = password ? "Enter your password" : "you@company.com";
    control.remove();
    label.htmlFor = control.id;
    const field = el("div", { class: "auth-field" });
    label.replaceWith(field);
    field.append(el("div", { class: "auth-label-row" }, label, password && recover));
    const wrapper = el("div", { class: "auth-input" },
      el("span", { class: "icon icon-" + (password ? "lock" : "mail"), "aria-hidden": "true" }), control);
    if (password) {
      const symbol = el("span", { class: "icon icon-eye", "aria-hidden": "true" });
      const toggle = el("button", { type: "button", class: "password-toggle", "aria-label": "Show password", onclick: () => {
        const showing = control.type === "password";
        control.type = showing ? "text" : "password";
        toggle.setAttribute("aria-label", showing ? "Hide password" : "Show password");
        symbol.className = "icon icon-eye" + (showing ? "-off" : "");
      } }, symbol);
      wrapper.append(toggle);
    }
    field.append(wrapper);
  }
  authShow(el("div", { class: "auth-heading" },
    el("div", { class: "auth-mark" }, el("img", { src: "/assets/crawpay-mark.svg", alt: "" })),
    el("h1", {}, "Login"), el("p", {}, "Sign in to your CrawPay dashboard.")),
  message && el("p", { role: "status" }, message), login,
  el("footer", { class: "auth-footer" }, el("span", {}, document.body.classList.contains("live")
    ? "Live payment environment" : "Sandbox test environment")));
  attachAuthEnvironment(view.querySelector(".auth-heading"), view.querySelector(".auth-footer"));
}

export async function enrol() {
  const data = await api("POST", "/auth/mfa/enrol");
  authShow(el("h1", {}, "Set up your authenticator"),
    el("p", {}, "Scan this with your authenticator app, or type the key, then enter the 6 digit code."),
    el("img", { src: data.qr, alt: "QR code for your authenticator app" }),
    el("p", {}, el("code", {}, data.secret)),
    form([{ name: "code", label: "Code", required: true, maxlength: 6, autocomplete: "one-time-code" }], "Confirm", async (v) => {
      const done = await api("POST", "/auth/mfa/verify", v);
      state.csrf = done.csrf_token;
      authShow(el("h1", {}, "Save your recovery codes"),
        el("p", {}, "Each works once if you lose your phone. They are shown only now."),
        el("div", { class: "secret" }, (done.recovery_codes || []).map((c) => el("div", {}, el("code", {}, c)))),
        button("I have saved them", start, ""));
    }));
}

function secondFactor() {
  const verify = async (v) => {
    state.csrf = (await api("POST", "/auth/mfa/verify", v)).csrf_token;
    await start();
  };
  const heading = el("div", { class: "auth-heading" },
    el("div", { class: "auth-mark" }, el("img", { src: "/assets/crawpay-mark.svg", alt: "" })),
    el("h1", {}, "Two-factor authentication"),
    el("p", {}, "Enter the 6-digit code from your authenticator app."));
  const body = el("div", { class: "factor-body" });
  const footer = el("footer", { class: "auth-footer factor-footer" });
  const back = el("button", { type: "button", class: "auth-link", onclick: async () => {
    back.disabled = true;
    try { await signOut(); } catch (error) { backError.textContent = error.message; }
    finally { back.disabled = false; }
  } }, "← Back to sign in");
  const backError = el("p", { class: "error", role: "alert" });
  footer.append(back, backError);

  function render(mode, focus = false) {
    heading.querySelector("p").textContent = mode === "code"
      ? "Enter the 6-digit code from your authenticator app." : "Enter one of your saved recovery codes.";
    if (mode === "recovery") {
      const recovery = form([{ name: "recovery_code", label: "Recovery code", required: true, maxlength: 32 }], "Verify", verify);
      recovery.className = "login-form factor-form";
      recovery.querySelector("input").placeholder = "Enter a recovery code";
      body.replaceChildren(recovery, el("button", { type: "button", class: "auth-link factor-toggle",
        onclick: () => render("code", true) }, "Use an authenticator code"));
      if (focus) recovery.querySelector("input").focus();
      return;
    }
    const cells = [];
    const error = el("p", { class: "error", role: "alert" });
    const submit = el("button", { type: "submit" }, "Verify");
    const distribute = (index, value) => {
      const digits = value.replace(/\D/g, "").slice(0, 6 - index);
      for (let n = 0; n < digits.length; n++) cells[index + n].value = digits[n];
      if (digits.length) {
        const next = cells[Math.min(index + digits.length, 5)];
        next.focus();
        next.select();
      }
    };
    for (let index = 0; index < 6; index++) {
      const cell = el("input", { type: "text", inputMode: "numeric", pattern: "[0-9]", required: true,
        autocomplete: index === 0 ? "one-time-code" : "off", "aria-label": `Digit ${index + 1} of 6`,
        oninput: (event) => {
          const value = event.target.value;
          event.target.value = "";
          distribute(index, value);
        },
        onpaste: (event) => { event.preventDefault(); distribute(index, event.clipboardData.getData("text")); },
        onkeydown: (event) => {
          if (event.key === "Backspace" && !cell.value && index > 0) { event.preventDefault(); cells[index - 1].focus(); }
          if (event.key === "ArrowLeft" && index > 0) { event.preventDefault(); cells[index - 1].focus(); }
          if (event.key === "ArrowRight" && index < 5) { event.preventDefault(); cells[index + 1].focus(); }
        }, onfocus: () => cell.select() });
      cells.push(cell);
    }
    const otp = el("form", { class: "login-form factor-form", onsubmit: async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const code = cells.map((cell) => cell.value).join("");
      if (!/^\d{6}$/.test(code)) { error.textContent = "Enter all six digits."; return; }
      submit.disabled = true;
      submit.textContent = "Verifying...";
      error.textContent = "";
      try { await verify({ code }); } catch (failure) { error.textContent = failure.message; }
      finally { submit.disabled = false; submit.textContent = "Verify"; }
    } }, el("fieldset", { class: "otp-field" }, el("legend", {}, "Authenticator code"),
      el("div", { class: "otp-cells" }, cells)), error, el("div", { class: "row" }, submit));
    body.replaceChildren(otp, el("button", { type: "button", class: "auth-link factor-toggle",
      onclick: () => render("recovery", true) }, "Lost your phone? Use a recovery code"));
    if (focus) cells[0].focus();
  }
  render("code");
  authShow(heading, body, footer);
  attachAuthEnvironment(heading, footer);
}

const ROUTES = {
  overview: [() => state.me.user.organization_id ? can("transactions.view") : can("organizations.view"), "Overview",
    (id) => state.me.user.organization_id ? overview(id) : platformHome()],
  payments: [() => can("transactions.view"), "Payments", (id) => id ? payment(id) : payments()],
  attention: [() => can("transactions.view"), "Needs attention", attention],
  takings: [() => Boolean(state.me.user.organization_id) && can("transactions.view"), "Takings", takings],
  "client-report": [() => Boolean(state.me.user.organization_id) && can("transactions.view"), "By client", clientReport],
  clients: [() => can("clients.view"), "Clients", (id) => id ? client(id) : clients()],
  users: [() => can("users.view"), "Users", users],
  roles: [() => can("roles.view"), "Roles", roles],
  organization: [() => state.me.user.organization_id && (can("organization.view") || can("organization.delete")),
    "Organization", organization],
  audit: [() => can("audit_logs.view"), "Audit log", audit],
  orgs: [() => !state.me.user.organization_id && can("organizations.view"), "Organizations", organizations],
  requests: [() => !state.me.user.organization_id && can("organizations.view"), "Requests", requests],
  account: [() => true, "Account", () => account(enrol)],
};

const SECTIONS = [
  ["Workspace", [
    ["overview", "layout-dashboard"], ["Payments", "credit-card", ["payments", "attention"]],
    ["Reports", "activity", ["takings", "client-report"]],
    ["Developers", "code-xml", ["clients"]],
  ]],
  ["Administration", [
    ["Team", "users", ["users", "roles"]], ["Settings", "settings", ["organization"]],
    ["audit", "scroll-text"], ["orgs", "settings"], ["requests", "inbox"],
  ]],
];

function icon(name) { return el("span", { class: "icon icon-" + name, "aria-hidden": "true" }); }

function navigation() {
  const nav = el("nav", { class: "sidebar-navigation", "aria-label": "Dashboard navigation" });
  for (const [heading, items] of SECTIONS) {
    const entries = [];
    for (const [key, image, children] of items) {
      if (children) {
        const visible = children.filter((child) => ROUTES[child][0]());
        if (!visible.length) continue;
        entries.push(el("details", { class: "nav-group" },
          el("summary", {}, icon(image), el("span", { class: "nav-label" }, key), icon("chevron-right")),
          el("div", { class: "nav-children" }, ...visible.map((child) =>
            el("a", { href: "#" + child }, child === "payments" ? "All payments" : ROUTES[child][1],
              child === "attention" && el("span", { class: "attention-nav-count", hidden: true }))))));
      } else if (ROUTES[key][0]()) {
        entries.push(el("a", { href: "#" + key }, icon(image), ROUTES[key][1]));
      }
    }
    if (entries.length) nav.append(el("div", { class: "nav-section" },
      el("div", { class: "nav-section-title" }, heading), ...entries));
  }
  return nav;
}

function sidebarFooter(me) {
  const roles = me.user.roles?.join(", ") || (me.user.organization_id ? "Workspace member" : "Platform account");
  const status = el("span", { class: "sidebar-health", role: "status" },
    el("span", { class: "health-dot", "aria-hidden": "true" }), "API status: Checking");
  const links = el("div", { class: "sidebar-resources" });
  if (me.api_docs_url === "/docs") links.append(el("a", { href: "/docs", target: "_blank", rel: "noopener" }, "API Docs"));
  if (me.support_email && /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(me.support_email)) {
    links.append(el("a", { href: "mailto:" + encodeURIComponent(me.support_email) }, "Support"));
  }
  const footer = el("footer", { class: "sidebar-footer" }, status, links,
    el("a", { href: "#account", class: "sidebar-account" },
      el("span", { class: "sidebar-avatar", "aria-hidden": "true" }, me.user.name?.trim()[0]?.toUpperCase() || "A"),
      el("span", { class: "sidebar-account-meta" }, el("strong", {}, "Account"),
        el("small", {}, me.user.name + " · " + roles))));
  return footer;
}

let healthTimer;
function watchApiHealth() {
  clearInterval(healthTimer);
  const check = async () => {
    if (!state.me) { clearInterval(healthTimer); return; }
    let operational = false;
    try {
      const response = await fetch("/health", { cache: "no-store", signal: AbortSignal.timeout(5000) });
      operational = response.ok && (await response.json()).status === "ok";
    } catch { /* Report the failed health check. */ }
    root.querySelectorAll(".sidebar-health").forEach((node) => {
      node.classList.toggle("is-operational", operational);
      node.replaceChildren(el("span", { class: "health-dot", "aria-hidden": "true" }),
        operational ? "API status: Operational" : "API status: Unavailable");
    });
  };
  check();
  healthTimer = setInterval(check, 60000);
}

function layout(me) {
  restoreEnvironment();
  root.className = "dashboard";
  view.className = "dashboard-view";
  root.querySelectorAll(".dashboard-header, .sidebar, .mobile-nav, #banner").forEach((n) => n.remove());
  const drawer = el("dialog", { class: "mobile-nav", "aria-label": "Navigation menu" });
  const open = button("Menu", () => drawer.showModal());
  open.className = "menu-trigger plain";
  open.prepend(icon("menu"));
  drawer.append(el("div", { class: "drawer-heading" }, el("strong", {}, "CrawPay"),
    button("Close", () => drawer.close())), navigation(), sidebarFooter(me));
  drawer.addEventListener("click", (event) => {
    if (event.target.closest("a")) drawer.close();
  });
  const workspace = el("details", { class: "workspace-menu" },
    el("summary", {}, el("span", { class: "workspace-name" }, me.user.organization_name || "CrawPay platform"),
      el("span", { class: "workspace-user" }, me.user.name)),
    el("div", { class: "workspace-options" }, el("a", { href: "#account", onclick: () => { workspace.open = false; } }, "My account")));
  const environment = document.querySelector(".environment-corner");
  if (environment) {
    environment.querySelector(".env").prepend(el("span", { class: "status-dot", "aria-hidden": "true" }));
    const siteLink = environment.querySelector(".env-link");
    if (siteLink) workspace.querySelector(".workspace-options").append(siteLink);
  }
  const logout = button("Sign out", signOut, "header-signout");
  logout.prepend(icon("log-out"));
  const header = el("header", { class: "dashboard-header" },
    el("div", { class: "header-location" }, open, el("nav", { class: "breadcrumbs", "aria-label": "Breadcrumb" },
      el("span", {}, me.user.organization_id ? "Workspace" : "Platform"), el("span", { "aria-hidden": "true" }, "/"),
      el("strong", { class: "breadcrumb-current" }, "Overview"))),
    el("div", { class: "header-actions" }, environment, workspace, logout));
  root.prepend(header, el("aside", { class: "sidebar" },
    el("div", { class: "sidebar-brand" }, el("span", { class: "sidebar-mark" },
      el("img", { src: "/assets/crawpay-mark.svg", alt: "" })),
      el("div", {}, el("span", { class: "sidebar-name" }, "CrawPay"), el("small", {}, "by Yamacraw"))),
    navigation(), sidebarFooter(me)), drawer);
  watchApiHealth();
  if (can("transactions.view")) {
    api("GET", "/transactions/attention").then(updateAttentionCount).catch(() => {});
  }
}

let turn = 0;
let paymentToRestore = null;
let paymentReturn = "payments";
export async function route(event) {
  if (!state.me) return;
  const [name, id] = location.hash.slice(1).split("/");
  const allowed = Object.keys(ROUTES).filter((k) => ROUTES[k][0]());
  const current = name || allowed[0];
  if (current === "payments" && id && /^\d+$/.test(id)) {
    paymentToRestore = id;
    if (event?.oldURL) {
      const previous = new URL(event.oldURL).hash;
      paymentReturn = previous === "#attention" ? "attention" : "payments";
    }
  }
  const breadcrumb = root.querySelector(".breadcrumb-current");
  if (breadcrumb) breadcrumb.textContent = ROUTES[current]?.[1] || "Page not found";
  const workspace = root.querySelector(".workspace-menu");
  if (workspace) workspace.open = false;
  root.querySelectorAll(".sidebar a, .mobile-nav a").forEach((a) => {
    if (a.hash === "#" + current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  root.querySelectorAll(".nav-group").forEach((group) => {
    group.open = Boolean(group.querySelector('a[aria-current="page"]'));
  });
  const mine = ++turn;
  if (!allowed.includes(current)) {
    show(el("section", { class: "state-panel" },
      el("h1", {}, Object.hasOwn(ROUTES, current) ? "You do not have access" : "Page not found"),
      el("p", {}, Object.hasOwn(ROUTES, current) ? "Your account cannot open this page." : "This address does not exist."),
      el("a", { href: "#" + (allowed.includes("overview") ? "overview" : allowed[0]) },
        allowed.includes("overview") ? "Back to overview" : "Back to dashboard")));
    return;
  }
  show(el("p", { class: "loading-state", role: "status" }, "Loading"));
  try {
    const isPaymentPanel = current === "payments" && Boolean(id);
    if (isPaymentPanel && (!/^\d+$/.test(id) || Number(id) < 1)) throw new Error("Payment not found.");
    const [nodes, panel] = isPaymentPanel
      ? await Promise.all([paymentReturn === "attention" ? attention() : payments(), payment(Number(id), paymentReturn)])
      : [await ROUTES[current][2](Number(id) || null), null];
    if (mine === turn && state.me) {
      show(...nodes);
      const title = view.querySelector("h1");
      if (title) {
        const period = current === "overview" ? view.querySelector(".period-selector") : null;
      const actions = (!id || isPaymentPanel) && ["payments", "clients", "users", "roles", "takings"].includes(current) ? view.querySelector(".page-actions") : null;
      const subtitle = !id ? view.querySelector(".clients-subtitle, .team-subtitle, .attention-subtitle, .report-subtitle") : null;
        const toolbar = el("div", { class: "page-heading" });
        title.replaceWith(toolbar);
        if (actions) toolbar.classList.add("has-page-actions");
        const heading = subtitle ? el("div", { class: "page-title-copy" }, title, subtitle) : title;
        toolbar.append(heading, ...(period ? [period] : []), ...(actions ? [actions] : []), button("Refresh", route));
      }
      if (panel) {
        view.append(panel);
        panel.showModal();
      } else if ((current === "payments" || current === "attention") && paymentToRestore) {
        const link = view.querySelector(`a[href="#payments/${paymentToRestore}"]`);
        if (link) link.focus();
        paymentToRestore = null;
        paymentReturn = "payments";
      } else if (current !== "payments") paymentToRestore = null;
    }
  } catch (error) {
    if (mine === turn && state.me) show(el("p", { class: "error" }, error.message));
  }
}
window.addEventListener("hashchange", route);
window.addEventListener("refresh", route);

async function signOut() {
  await api("POST", "/auth/logout");
  channel.postMessage("out");
  signedOut("You have signed out.");
}

// Only what a person does keeps the session alive: asking how long is left does not.
function watchSession() {
  clearInterval(timer);
  const banner = el("div", { id: "banner", role: "alert", hidden: true });
  root.prepend(banner);
  const check = async () => {
    try {
      const t = await api("GET", "/auth/session-time");
      banner.hidden = t.seconds_left > 60;
      const final = t.absolute_left <= 60;
      banner.replaceChildren(final ? "Your sign-in time is ending. Save your work and sign in again. "
        : "You will be signed out within a minute. ",
      final ? "" : button("Stay signed in", async () => { await api("GET", "/auth/me"); banner.hidden = true; }, ""));
    } catch (error) { /* 401 already signed us out; a network fault is retried */ }
  };
  timer = setInterval(check, 20000);
}
for (const kind of ["pointerdown", "keydown"]) {
  document.addEventListener(kind, () => {
    if (state.me && Date.now() - state.lastRequest > 120000) api("GET", "/auth/me").catch(() => {});
  });
}

export async function start() {
  let me;
  try {
    me = await api("GET", "/auth/me");
  } catch (error) {
    if (error.status === 401) return signIn("");
    return show(el("p", { class: "error" }, error.message));
  }
  state.csrf = me.csrf_token;
  if (me.mfa_enrolment_required) return enrol();
  if (me.mfa_pending) return secondFactor();
  state.me = me;
  layout(me);
  watchSession();
  await route();
}

start();
