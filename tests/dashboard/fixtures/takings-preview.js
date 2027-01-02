// Local-only report preview. No requests go to a payment service.
const empty = new URLSearchParams(location.search).has("empty");
const clientPreview = new URLSearchParams(location.search).has("client");
const response = (data) => new Response(JSON.stringify({ success: true, data }));
window.fetch = async (url) => {
  const path = new URL(url, location.origin);
  if (path.pathname === "/health") return new Response(JSON.stringify({ status: "ok" }));
  if (path.pathname === "/api/v1/auth/me") return response({
    user: { id: 1, organization_id: 1, organization_name: "Sample organization", name: "Preview" },
    environment: "sandbox", csrf_token: "preview", permissions: ["transactions.view", "transactions.export", "clients.view"],
  });
  if (path.pathname === "/api/v1/auth/session-time") return response({ seconds_left: 1800, absolute_left: 28800 });
  if (path.pathname === "/api/v1/transactions/attention") return response({ counts: { unknown: 0, overdue: 0 } });
  if (path.pathname === "/api/v1/reports/clients") {
    return response(empty ? [] : ["Acme Checkout", "Mobi Store", "Green Shop", "Kibo Market", "Lake Payments",
      "Nairobi Retail", "Coast Commerce", "Hilltop Market"].map((client, i) => ({
      client_id: i + 1, client, total: (8 - i) * 24000, successful: (8 - i) * 12,
      attempts: (8 - i) * 12 + 2, success_rate: Math.round(1000 * ((8 - i) * 12) / ((8 - i) * 12 + 2)) / 10,
    })));
  }
  if (path.pathname === "/api/v1/reports/takings") {
    const first = path.searchParams.get("date_from"), last = path.searchParams.get("date_to");
    const group = path.searchParams.get("group");
    const days = (Date.parse(last) - Date.parse(first)) / 86400000 + 1;
    const periods = new Map();
    for (let i = 0; i < days; i++) {
      const day = new Date(Date.parse(first) + i * 86400000).toISOString().slice(0, 10);
      const period = group === "month" ? day.slice(0, 7) : day;
      const successful = empty ? 0 : 4 + (i * 13 % 19), finished = empty ? 0 : successful + 2;
      const row = periods.get(period) || { period, successful: 0, finished: 0, attempts: 0, total: 0 };
      row.successful += successful;
      row.finished += finished;
      row.attempts += finished + (empty ? 0 : 1);
      row.total += successful * 1800;
      periods.set(period, row);
    }
    return response([...periods.values()].map((row) => ({ ...row,
      success_rate: row.finished ? Math.round(1000 * row.successful / row.finished) / 10 : null })));
  }
  return new Response(JSON.stringify({ message: "Unavailable in preview." }), { status: 404 });
};
location.hash = clientPreview ? "#client-report" : "#takings";
await import("/assets/app.js?v=d4-1");
