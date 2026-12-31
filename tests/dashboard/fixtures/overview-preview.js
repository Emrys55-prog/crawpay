// Local design preview only. Requests stay in this browser and use sample data.
const empty = new URLSearchParams(location.search).has("empty");
const today = new Date(Date.now() + 3 * 60 * 60 * 1000).toISOString().slice(0, 10);
const end = new Date(today + "T12:00:00Z");
const daily = Array.from({ length: 30 }, (_, i) => {
  const day = new Date(end);
  day.setUTCDate(day.getUTCDate() - 29 + i);
  const successful = empty ? 0 : 12 + (i * 13 % 29);
  return { period: day.toISOString().slice(0, 10), successful, attempts: empty ? 0 : successful + 2,
    total: successful * 1800, success_rate: empty ? null : 95 };
});
function figures(days) {
  const rows = daily.slice(-days);
  const total = rows.reduce((n, d) => n + d.total, 0);
  const successful = rows.reduce((n, d) => n + d.successful, 0);
  return { total, successful, attempts: empty ? 0 : successful + days * 2, success_rate: empty ? null : 94.8,
    previous: { total: Math.round(total * .88), successful: Math.round(successful * .9),
      attempts: Math.round(successful * .95), success_rate: empty ? null : 92.1 } };
}
const fixtures = {
  "/api/v1/auth/me": { user: { id: 1, organization_id: 1, organization_name: "Sample organization", name: "Preview" },
    environment: "sandbox", simulation_available: true, csrf_token: "preview", permissions: ["transactions.view",
      "transactions.view_details", "transactions.export", "organization.view", "payments.configure", "payments.initiate", "clients.view", "clients.create", "clients.update", "clients.revoke_credentials"] },
  "/api/v1/auth/session-time": { seconds_left: 1800, absolute_left: 28800 },
  "/api/v1/reports/overview": { today: figures(1), last_7_days: figures(7), last_30_days: figures(30) },
  "/api/v1/reports/takings?group=day": daily,
  "/api/v1/organization/setup": { steps: { credentials: !empty, client: !empty, webhook: false, first_payment: !empty }, complete: false },
  "/api/v1/transactions?per_page=5&newest=true": { items: empty ? [] : Array.from({ length: 5 }, (_, i) => ({
    id: i + 1, merchant_reference: "ORDER-" + (1048 - i), amount: 1500 + i * 350,
    created_at: today + "T09:00:00Z", status: ["SUCCESS", "SUCCESS", "PENDING", "SUCCESS", "FAILED"][i] })) },
  "/api/v1/transactions/clients": [{ id: 1, name: "Sample client", status: "active" }],
  "/api/v1/auth/logout": {},
};
const sampleClients = empty ? [] : [{ id: 1, name: "Sample client", environment: "sandbox", status: "active",
  api_key_id: "mk_test_0123456789abcdef0123456789abcdef" }];
const teamPermissions = [
  ["payments.initiate", "Initiate payments from the dashboard"], ["payments.view", "View payment settings"],
  ["payments.configure", "Configure M-Pesa credentials"], ["transactions.view", "View the transaction list"],
  ["transactions.view_details", "View transaction details"], ["transactions.export", "Export transactions"],
  ["clients.view", "View merchant clients"], ["clients.create", "Register merchant clients"],
  ["clients.update", "Update merchant clients"], ["clients.revoke_credentials", "Rotate or revoke client API credentials"],
  ["users.view", "View users"], ["users.create", "Create users"], ["users.update", "Update users"], ["users.disable", "Disable users"],
  ["roles.view", "View roles"], ["roles.create", "Create roles"], ["roles.update", "Update roles"],
  ["roles.delete", "Delete roles"], ["roles.assign", "Assign roles to users"], ["organization.view", "View the organization profile"],
  ["organization.update", "Update organization contacts"], ["organization.delete", "Delete or restore the organization"],
  ["audit_logs.view", "View audit logs"],
].map(([name, description]) => ({ name, description }));
fixtures["/api/v1/auth/me"].permissions = teamPermissions.map((p) => p.name);
fixtures["/api/v1/auth/me"].mfa_enrolled = true;
fixtures["/api/v1/auth/me"].user.email = "preview@example.com";
fixtures["/api/v1/auth/me"].user.roles = ["Client Admin"];
fixtures["/api/v1/auth/me"].support_email = "support@example.com";
fixtures["/api/v1/audit-log?page=1"] = { page: 1, per_page: 25, total: 4, items: [
  { action: "mfa.verified", user_email: "preview@example.com", resource_type: null, details: null,
    ip_address: "192.0.2.10", created_at: today + "T09:00:00Z" },
  { action: "login.failed", user_email: null, resource_type: null, details: null,
    ip_address: "192.0.2.20", created_at: today + "T08:00:00Z" },
  { action: "client.created", user_email: "preview@example.com", resource_type: "client", resource_id: 1,
    details: { environment: "sandbox" }, ip_address: "192.0.2.10", created_at: today + "T07:00:00Z" },
  { action: "mfa.enrolled", user_email: "preview@example.com", resource_type: null, details: null,
    ip_address: "192.0.2.10", created_at: today + "T06:00:00Z" },
] };
fixtures["/api/v1/permissions"] = teamPermissions;
fixtures["/api/v1/roles"] = [{ id: 1, name: "Client Admin", is_system: true, permissions: teamPermissions.map((p) => p.name) }];
fixtures["/api/v1/users"] = [{ id: 1, name: "Preview", email: "preview@example.com", status: "active", password_set: true,
  roles: [{ id: 1, name: "Client Admin" }] }];
fixtures["/api/v1/organization"] = { name: "Sample organization", reference: "SAMPLE-KE", status: "active",
  contact_email: "admin@example.com", contact_phone: null };
fixtures["/api/v1/organization/recovery-requests"] = [];
fixtures["/api/v1/organization/deletion"] = null;
window.fetch = async (url, options = {}) => {
  if (url === "/health") return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
  if (url === "/api/v1/roles" && options.method === "POST") {
    const values = JSON.parse(options.body);
    fixtures["/api/v1/roles"].push({ ...values, id: Date.now(), is_system: false });
    return new Response(JSON.stringify({ success: true, data: values }), { status: 201 });
  }
  if (url === "/api/v1/clients?per_page=100&page=1") {
    return new Response(JSON.stringify({ success: true, data: { items: sampleClients, total: sampleClients.length, page: 1, per_page: 100 } }));
  }
  if (url === "/api/v1/clients" && options.method === "POST") {
    const values = JSON.parse(options.body);
    const client = { id: sampleClients.length + 1, name: values.name, environment: "sandbox", status: "active",
      api_key_id: "mk_test_0123456789abcdef0123456789abcdef" };
    sampleClients.push(client);
    return new Response(JSON.stringify({ success: true, data: { ...client, api_secret: "sk_test_preview_only_not_a_real_secret" } }), { status: 201 });
  }
  if (typeof url === "string" && url.startsWith("/api/v1/transactions?") && !(url in fixtures)) {
    const page = Number(new URL(url, location.origin).searchParams.get("page") || 1);
    const items = empty ? [] : Array.from({ length: 5 }, (_, i) => ({ id: i + 1,
      merchant_reference: "DASH-ORDER-" + (1048 - i), client: "Sample client", phone: "254712***678",
      amount: 1500 + i * 350, created_at: today + "T09:00:00Z", status: ["SUCCESS", "SUCCESS", "PENDING", "SUCCESS", "FAILED"][i] }));
    return new Response(JSON.stringify({ success: true, data: { items, total: items.length, page, per_page: 25 } }),
      { status: 200, headers: { "Content-Type": "application/json" } });
  }
  if (!(url in fixtures)) return new Response(JSON.stringify({ message: "Unavailable in the sample preview." }), { status: 404 });
  return new Response(JSON.stringify({ success: true, data: fixtures[url] }), { status: 200, headers: { "Content-Type": "application/json" } });
};
await import("/assets/app.js?v=d8-1");
