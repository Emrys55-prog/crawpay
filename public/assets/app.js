import { api, ask, button, can, el, form, notice, state } from "./core.js";
import { account, audit, organization, organizations, overview, platformHome, requests, roles, users } from "./admin.js";
import { client, clients, payment, payments } from "./work.js";

const view = document.getElementById("view");
const root = document.getElementById("app");
const channel = new BroadcastChannel("session");
let timer = null;

function show(...nodes) { view.replaceChildren(...nodes.filter(Boolean)); }

function signedOut(message = "") {
  clearInterval(timer);
  state.me = state.csrf = null;
  document.querySelectorAll("dialog").forEach((d) => d.close());
  root.querySelectorAll("header, #banner").forEach((n) => n.remove());
  signIn(message);
}
state.onSignedOut = () => { if (state.me) signedOut("You were signed out. Sign in again."); };
channel.onmessage = () => { if (state.me) signedOut("You signed out in another tab."); };
// A page restored by the Back button must not show what was on it before.
window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

function signIn(message) {
  show(el("div", {}, el("h1", {}, "Sign in"), message && el("p", {}, message),
    form([{ name: "email", label: "Email", type: "email", required: true, autocomplete: "username" },
      { name: "password", label: "Password", type: "password", required: true }], "Sign in", async (v) => {
      const data = await api("POST", "/auth/login", v);
      state.csrf = data.csrf_token;
      await start();
    }),
    button("I cannot get into my account", () => ask("Recover your account",
      [{ name: "email", label: "Email", type: "email", required: true }], "Send recovery email", async (v) => {
        await api("POST", "/auth/recovery-request", v);
        notice("If that account can be recovered, we have sent it an email.");
      }))));
  view.className = "card";
}

export async function enrol() {
  const data = await api("POST", "/auth/mfa/enrol");
  show(el("h1", {}, "Set up your authenticator"),
    el("p", {}, "Scan this with your authenticator app, or type the key, then enter the 6 digit code."),
    el("img", { src: data.qr, alt: "QR code for your authenticator app" }),
    el("p", {}, el("code", {}, data.secret)),
    form([{ name: "code", label: "Code", required: true, maxlength: 6, autocomplete: "one-time-code" }], "Confirm", async (v) => {
      const done = await api("POST", "/auth/mfa/verify", v);
      state.csrf = done.csrf_token;
      show(el("h1", {}, "Save your recovery codes"),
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
  show(el("h1", {}, "Second step"),
    form([{ name: "code", label: "Code from your authenticator", required: true, maxlength: 6, autocomplete: "one-time-code" }], "Verify", verify),
    el("h2", {}, "Lost your phone?"),
    form([{ name: "recovery_code", label: "Recovery code", required: true, maxlength: 32 }], "Use recovery code", verify));
}

const ROUTES = {
  overview: [() => state.me.user.organization_id ? can("transactions.view") : can("organizations.view"), "Overview",
    (id) => state.me.user.organization_id ? overview(id) : platformHome()],
  payments: [() => can("transactions.view"), "Payments", (id) => id ? payment(id) : payments()],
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

let turn = 0;
export async function route() {
  if (!state.me) return;
  const [name, id] = location.hash.slice(1).split("/");
  const allowed = Object.keys(ROUTES).filter((k) => ROUTES[k][0]());
  const current = allowed.includes(name) ? name : allowed[0];
  root.querySelectorAll("nav a").forEach((a) => {
    if (a.hash === "#" + current) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  const mine = ++turn;
  show(el("p", {}, "Loading"));
  try {
    const nodes = await ROUTES[current][2](Number(id) || null);
    if (mine === turn && state.me) show(...nodes);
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
  view.className = "";
  root.querySelectorAll("header, #banner").forEach((n) => n.remove());
  root.prepend(el("header", {}, el("strong", {}, me.user.name),
    el("nav", {}, Object.entries(ROUTES).filter(([, r]) => r[0]()).map(([key, r]) => el("a", { href: "#" + key }, r[1]))),
    button("Refresh", route), button("Sign out", signOut)));
  watchSession();
  await route();
}

start();
