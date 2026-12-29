// Overview, users, roles, organization, audit log, account, and the Super Admin screens.
import { api, ask, button, can, confirmThen, el, facts, form, money, notice, pager, state, table, when } from "./core.js";

const reload = () => window.dispatchEvent(new Event("refresh"));
const after = (promise) => promise.then(reload);
const link = (data) => notice(data.setup_token
  ? `Emailed. For testing only: ${location.origin}/link#setup=${data.setup_token}`
  : "A link to set the password was emailed to them.");
let auditPage = 1, orgPage = 1, orgSearch = "";

export async function overview() {
  const s = await api("GET", "/transactions/summary?days=7");
  const top = Math.max(1, ...s.daily.map((d) => d.total));
  return [el("h1", {}, "Last 7 days"), el("p", { class: "money" }, money(s.successful_total)),
    el("p", { class: "muted" }, "Received in successful payments"),
    facts(Object.entries(s.counts).map(([k, v]) => [k, v])),
    table(["Day", "Payments", "Amount", ""], s.daily.map((d) => [d.date, d.count, money(d.total),
      el("meter", { max: top, value: d.total, "aria-label": money(d.total) })]), "")];
}

export async function platformHome() {
  const o = await api("GET", "/platform/overview");
  return [el("h1", {}, "Platform"), el("h2", {}, "Organizations"),
    facts(Object.entries(o.organizations)), el("h2", {}, "Waiting for you"),
    facts([["Live account requests", o.waiting.live_requests], ["Recovery requests", o.waiting.recovery],
      ["Deletion requests", o.waiting.deletion]]), el("p", {}, el("a", { href: "#requests" }, "Open requests"))];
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
  return [el("h1", {}, "Users"), el("div", { class: "row" }, can("users.create") && button("New user", add, "")),
    table(["Name", "Email", "Status", "Roles", "Actions"], list.map((u) => {
      const mine = u.id === state.me.user.id;
      return [u.name, u.email, u.password_set ? u.status : u.status + ", no password yet", u.roles.map((r) => r.name).join(", "),
        el("div", { class: "row" },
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

export async function roles() {
  const [list, permissions] = await Promise.all([api("GET", "/roles"), api("GET", "/permissions")]);
  const editor = el("div");
  const edit = (role) => {
    const boxes = permissions.map((p) => el("label", { class: "check" },
      el("input", { type: "checkbox", value: p.name, checked: role.permissions?.includes(p.name) }), p.description));
    editor.replaceChildren(el("h2", {}, role.id ? "Edit " + role.name : "New role"),
      form([{ name: "name", label: "Name", required: true, value: role.name }], "Save role", async (v) => {
        const body = { name: v.name, permissions: boxes.map((b) => b.firstChild).filter((i) => i.checked).map((i) => i.value) };
        await (role.id ? api("PATCH", "/roles/" + role.id, body) : api("POST", "/roles", body));
        reload();
      }), ...boxes);
    editor.scrollIntoView();
  };
  return [el("h1", {}, "Roles"), el("div", { class: "row" }, can("roles.create") && button("New role", async () => edit({}), "")),
    table(["Role", "Permissions", "Actions"], list.map((r) => [r.name, (r.permissions || []).length, r.is_system ? "Built in" :
      el("div", { class: "row" }, can("roles.update") && button("Edit", async () => edit(r)),
        can("roles.delete") && button("Delete", () => after(confirmThen(`Delete ${r.name}?`, "Delete", () => api("DELETE", "/roles/" + r.id))), "danger"))]),
    "No roles."), editor];
}

export async function organization() {
  const nodes = [el("h1", {}, "Organization")];
  const environment = state.me.environment;
  if (can("organization.view")) {
    const o = await api("GET", "/organization");
    nodes.push(facts([["Name", o.name], ["Reference", o.reference], ["Contact email", o.contact_email],
      ["Contact phone", o.contact_phone], ["Status", o.status]]),
    can("organization.update") && button("Edit contacts", () => after(ask("Contacts", [
      { name: "contact_email", label: "Email", type: "email", value: o.contact_email, required: true },
      { name: "contact_phone", label: "Phone", value: o.contact_phone }], "Save", (v) => api("PATCH", "/organization", v)))));
  }
  if (can("payments.view")) {
    const found = await api("GET", "/organization/credentials/" + environment).catch((e) => {
      if (e.status === 404) return null; throw e; });
    nodes.push(el("h2", {}, "M-Pesa credentials"), found ? facts([["Shortcode", found.shortcode], ["Till", found.till_number],
      ["Type", found.transaction_type], ["Consumer key", found.consumer_key_hint], ["Changed", when(found.updated_at)]])
      : el("p", { class: "muted" }, "None stored for this site yet."));
    if (can("payments.configure")) {
      const secret = (name, label) => ({ name, label, type: "password", required: true, autocomplete: "new-password" });
      nodes.push(button(found ? "Replace credentials" : "Add credentials", () => after(ask("M-Pesa credentials", [
        { name: "shortcode", label: "Shortcode", required: true }, { name: "till_number", label: "Till or shortcode receiving", required: true },
        { name: "transaction_type", label: "Type", options: [["CustomerPayBillOnline", "Paybill"], ["CustomerBuyGoodsOnline", "Buy goods"]] },
        secret("consumer_key", "Consumer key"), secret("consumer_secret", "Consumer secret"), secret("passkey", "Passkey")],
      "Save credentials", (v) => api("PUT", "/organization/credentials/" + environment, v))), ""));
    }
  }
  if (can("organization.delete")) {
    // Client Administrators only; the server decides.
    try {
      const [recovery, deletion] = await Promise.all([api("GET", "/organization/recovery-requests"), api("GET", "/organization/deletion")]);
      nodes.push(el("h2", {}, "Account recovery requests"), table(["Email", "State", "Releases", ""], recovery.map((r) => [
        r.email, r.state, when(r.release_at), button("Cancel request", async () => { await api("POST", `/organization/recovery-requests/${r.id}/cancel`); reload(); }, "danger")]),
      "None."));
      const open = deletion && ["requested", "confirmed", "started"].includes(deletion.state);
      nodes.push(el("h2", {}, "Delete this organization"), open ? facts([["State", deletion.state], ["Erased after", when(deletion.erase_after)]])
        : el("p", {}, "This starts a written deletion request."),
      open ? button("Cancel or restore", () => after(confirmThen("Keep this organization?", "Cancel or restore", () => api("DELETE", "/organization/deletion"))))
        : button("Request deletion", () => after(ask("Request deletion", [{ name: "confirm", label: "Type: delete org", required: true }],
          "Request deletion", (v) => api("POST", "/organization/deletion", v))), "danger"));
    } catch (error) { if (error.status !== 403) throw error; }
  }
  return nodes;
}

export async function audit() {
  const data = await api("GET", "/audit-log?page=" + auditPage);
  return [el("h1", {}, "Audit log"),
    table(["When", "Who", "Action", "On", "Details", "Address"], data.items.map((a) => [when(a.created_at),
      a.by_platform ? "Platform administrator" : a.user_email || "System", a.action,
      a.resource_type ? `${a.resource_type} ${a.resource_id || ""}` : "", a.details ? JSON.stringify(a.details) : "", a.ip_address || ""]),
    "Nothing recorded yet."), pager(data, (page) => { auditPage = page; reload(); })];
}

export async function account(enrol) {
  return [el("h1", {}, "Account"), facts([["Name", state.me.user.name], ["Email", state.me.user.email]]),
    el("h2", {}, "Change password"), form([
      { name: "current_password", label: "Current password", type: "password", required: true },
      { name: "new_password", label: "New password (15 or more characters)", type: "password", required: true, autocomplete: "new-password" }],
    "Change password", async (v) => {
      state.csrf = (await api("POST", "/auth/change-password", v)).csrf_token;
      notice("Password changed. Other sessions were signed out.");
    }),
    el("h2", {}, "Authenticator"), state.me.mfa_enrolled ? el("p", {}, "Set up.") : button("Set up authenticator", enrol, "")];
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
