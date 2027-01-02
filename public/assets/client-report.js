// Client reporting uses the same Nairobi dates as Takings.
import { api, button, can, el, money } from "./core.js?v=d3-3";

const day = 86400000;
const clock = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Africa/Nairobi", year: "numeric", month: "2-digit", day: "2-digit",
});
function today() {
  const parts = Object.fromEntries(clock.formatToParts(new Date()).map((p) => [p.type, p.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}
const shift = (date, days) => new Date(Date.parse(date + "T00:00:00Z") + days * day).toISOString().slice(0, 10);
const labelDate = (date) => new Date(date + "T12:00:00Z").toLocaleDateString("en-KE", {
  timeZone: "UTC", day: "numeric", month: "short", year: "numeric",
});
const number = (n) => Number(n).toLocaleString("en-KE");
const selected = { preset: 30, first: "", last: "", top: 5, sort: "total", descending: true };
function preset(days) {
  selected.preset = days;
  selected.last = today();
  selected.first = shift(selected.last, 1 - days);
}
function initials(name) {
  return name.trim().split(/\s+/).slice(0, 2).map((part) => Array.from(part)[0] || "").join("").toUpperCase();
}
function identity(row, link = false) {
  return el("span", { class: "client-report-identity" },
    el("span", { class: "client-report-avatar", "aria-hidden": "true" }, initials(row.client)),
    link && can("clients.view") ? el("a", { href: "#clients/" + row.client_id }, row.client) : el("span", {}, row.client));
}
function summary(rows) {
  const totals = rows.reduce((a, row) => ({
    total: a.total + row.total, successful: a.successful + row.successful, attempts: a.attempts + row.attempts,
  }), { total: 0, successful: 0, attempts: 0 });
  const metrics = [
    ["Successful amount", money(totals.total), "Amount received"],
    ["Reporting clients", number(rows.length), "Clients with activity"],
    ["Successful payments", number(totals.successful), "Completed successfully"],
    ["Payment attempts", number(totals.attempts), "All payment requests"],
  ];
  return el("div", { class: "overview-metrics client-report-metrics" }, metrics.map(([name, value, hint]) =>
    el("section", { class: "overview-metric" }, el("h2", {}, name),
      el("p", { class: "metric-value" }, value), el("p", { class: "metric-comparison" }, hint))));
}
function rank(rows) {
  return [...rows].sort((a, b) => b.total - a.total || a.client.localeCompare(b.client) || a.client_id - b.client_id);
}
function bar(percent) {
  const graphic = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 100 8", preserveAspectRatio: "none",
    class: "client-report-bar", "aria-hidden": "true" })) graphic.setAttribute(k, v);
  for (const [width, cls] of [[100, "client-report-track"], [percent, "client-report-fill"]]) {
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    for (const [k, v] of Object.entries({ x: 0, y: 0, width, height: 8, rx: 2, class: cls })) rect.setAttribute(k, String(v));
    graphic.append(rect);
  }
  return graphic;
}
function ranking(rows) {
  const list = el("div", { class: "client-report-ranking" });
  const select = el("select", { "aria-label": "Clients shown in ranking" }, [5, 10].map((n) =>
    el("option", { value: n, selected: n === selected.top }, "Top " + n)));
  const draw = () => {
    const ordered = rank(rows);
    const max = ordered[0]?.total || 0;
    list.replaceChildren(...(ordered.length ? ordered.slice(0, selected.top).map((row, index) =>
      el("div", { class: "client-report-rank-row" }, el("span", { class: "client-report-rank" }, index + 1),
        identity(row), bar(max ? 100 * row.total / max : 0),
        el("strong", { class: "client-report-amount" }, money(row.total))))
      : [el("p", { class: "muted client-report-empty" }, "No client activity in this period. Try another date range.")]));
  };
  select.addEventListener("change", () => { selected.top = Number(select.value); draw(); });
  draw();
  return el("section", { class: "overview-panel" },
    el("div", { class: "overview-section-heading client-report-ranking-heading" }, el("h2", {}, "Client ranking"), select),
    el("p", { class: "section-description" }, "Ranked by successful amount."), list);
}
function breakdown(rows) {
  const columns = [["client", "Client"], ["total", "Successful amount"], ["successful", "Successful payments"],
    ["attempts", "Attempts"], ["success_rate", "Success rate"]];
  const section = el("section", { class: "overview-panel client-report-breakdown" }, el("h2", {}, "Client breakdown"));
  const table = el("table");
  const draw = (focusKey) => {
    const ordered = [...rows].sort((a, b) => {
      const x = a[selected.sort], y = b[selected.sort];
      if (x === null || y === null) return x === y ? a.client.localeCompare(b.client) : x === null ? 1 : -1;
      const diff = typeof x === "string" ? x.localeCompare(y) : x - y;
      return (selected.descending ? -diff : diff) || a.client.localeCompare(b.client) || a.client_id - b.client_id;
    });
    const head = el("tr", {}, columns.map(([key, title], i) => {
      const active = selected.sort === key;
      return el("th", { scope: "col", class: i ? "num" : "", ...(active ? { "aria-sort": selected.descending ? "descending" : "ascending" } : {}) },
        el("button", { type: "button", class: "client-report-sort", "data-sort": key, onclick: () => {
          if (active) selected.descending = !selected.descending;
          else { selected.sort = key; selected.descending = key !== "client"; }
          draw(key);
        } }, title, el("span", { "aria-hidden": "true" }, active ? selected.descending ? " ↓" : " ↑" : " ↕")));
    }));
    const body = el("tbody", {}, ordered.length ? ordered.map((row) => el("tr", {},
      el("th", { scope: "row" }, identity(row, true)), el("td", { class: "num" }, money(row.total)),
      el("td", { class: "num" }, number(row.successful)), el("td", { class: "num" }, number(row.attempts)),
      el("td", { class: "num" }, row.success_rate === null ? "—" : row.success_rate + "%")))
      : el("tr", {}, el("td", { colSpan: columns.length, class: "muted" }, "No client activity in this period.")));
    table.replaceChildren(el("thead", {}, head), body);
    if (focusKey) table.querySelector(`[data-sort="${focusKey}"]`)?.focus();
  };
  draw();
  section.append(el("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": "Client breakdown table" }, table));
  return section;
}

export async function clientReport() {
  if (!selected.first || (selected.preset && selected.last !== today())) preset(selected.preset || 30);
  const title = el("h1", {}, "By client");
  const subtitle = el("p", { class: "report-subtitle muted" }, "Review payment performance by merchant client.");
  const output = el("div");
  const status = el("p", { class: "report-range muted" });
  const error = el("p", { class: "error", role: "alert" });
  const first = el("input", { type: "date", min: "2000-01-01", max: "2100-01-01", required: true });
  const last = el("input", { type: "date", min: "2000-01-01", max: "2100-01-01", required: true });
  const custom = el("form", { class: "takings-custom", hidden: true }, el("label", {}, "From", first),
    el("label", {}, "To", last), el("button", { type: "submit" }, "Apply"));
  const controls = el("div", { class: "period-selector", role: "group", "aria-label": "Date range" });
  const filters = el("section", { class: "overview-panel takings-filters", "aria-label": "Report filters" }, controls, custom, status, error);
  let request = 0;
  function updateControls() {
    for (const control of controls.children) control.setAttribute("aria-pressed", String(control.dataset.days === String(selected.preset || "custom")));
    custom.hidden = Boolean(selected.preset);
    first.value = selected.first;
    last.value = selected.last;
    status.textContent = `${labelDate(selected.first)} – ${labelDate(selected.last)} · Nairobi time`;
  }
  async function load() {
    const mine = ++request;
    error.textContent = "";
    updateControls();
    output.replaceChildren(el("p", { class: "loading-state", role: "status" }, "Loading client report"));
    try {
      const rows = await api("GET", "/reports/clients?" + new URLSearchParams({ date_from: selected.first, date_to: selected.last }));
      if (mine === request) output.replaceChildren(summary(rows), ranking(rows), breakdown(rows));
    } catch (e) {
      if (mine === request) output.replaceChildren(el("section", { class: "overview-panel" },
        el("p", { role: "alert" }, "Couldn’t load the client report. " + e.message), button("Retry", load)));
    }
  }
  for (const [days, text] of [[7, "7 days"], [30, "30 days"], [90, "90 days"], [0, "Custom"]]) {
    controls.append(el("button", { type: "button", class: "period-button", "data-days": days || "custom", onclick: () => {
      if (!days) { selected.preset = 0; updateControls(); first.focus(); }
      else { preset(days); load(); }
    } }, text));
  }
  custom.addEventListener("submit", (event) => {
    event.preventDefault();
    const days = (Date.parse(last.value) - Date.parse(first.value)) / day + 1;
    if (!first.value || !last.value || !Number.isFinite(days) || days < 1 || days > 366) {
      error.textContent = "Choose a range of 1 to 366 days, with From on or before To.";
      return;
    }
    selected.first = first.value;
    selected.last = last.value;
    load();
  });
  await load();
  return [title, subtitle, filters, output];
}
