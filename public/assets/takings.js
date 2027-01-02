// Takings uses Nairobi calendar dates and the same report rows for the chart and table.
import { api, button, can, el, money } from "./core.js?v=d3-3";

const DAY = 86400000;
const clock = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Africa/Nairobi", year: "numeric", month: "2-digit", day: "2-digit",
});
const today = () => {
  const parts = Object.fromEntries(clock.formatToParts(new Date()).map((p) => [p.type, p.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
};
const shift = (date, days) => new Date(Date.parse(date + "T00:00:00Z") + days * DAY).toISOString().slice(0, 10);
const length = (first, last) => Math.round((Date.parse(last) - Date.parse(first)) / DAY) + 1;
const number = (value) => Number(value).toLocaleString("en-KE");
const dateLabel = (date, options = { day: "numeric", month: "short", year: "numeric" }) =>
  new Date((date.length === 7 ? date + "-01" : date) + "T12:00:00Z")
    .toLocaleDateString("en-KE", { ...options, timeZone: "UTC" });
const periodLabel = (date) => dateLabel(date, date.length === 7
  ? { month: "short", year: "numeric" } : undefined);
const svg = (tag, attrs, text) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  if (text !== undefined) node.textContent = text;
  return node;
};

const selection = { preset: 30, first: "", last: "", group: "day", metric: "total", compare: false };
function setPreset(days) {
  selection.preset = days;
  selection.last = today();
  selection.first = shift(selection.last, 1 - days);
  selection.group = days > 60 ? "month" : "day";
}
function query(first = selection.first, last = selection.last) {
  return new URLSearchParams({ date_from: first, date_to: last, group: selection.group }).toString();
}
function figures(rows) {
  const sums = rows.reduce((a, row) => {
    for (const key of ["total", "successful", "attempts", "finished"]) a[key] += row[key];
    return a;
  }, { total: 0, successful: 0, attempts: 0, finished: 0 });
  sums.success_rate = sums.finished ? Math.round(1000 * sums.successful / sums.finished) / 10 : null;
  return sums;
}
function change(value, previous, rate) {
  if (value === null || previous === null) return "No comparison available";
  if (rate) {
    const delta = Math.round((value - previous) * 10) / 10;
    return `${delta > 0 ? "↑" : delta < 0 ? "↓" : "→"} ${Math.abs(delta)} pp vs previous period`;
  }
  if (!previous) return "No previous activity";
  const delta = Math.round((value - previous) / previous * 1000) / 10;
  return `${delta > 0 ? "↑" : delta < 0 ? "↓" : "→"} ${Math.abs(delta)}% vs previous period`;
}
function metricCards(current, previous) {
  const items = [
    ["Successful amount", "total", "Amount received"], ["Successful payments", "successful", "Completed successfully"],
    ["Payment attempts", "attempts", "All payment requests"], ["Success rate", "success_rate", "Of finished payments"],
  ];
  return el("div", { class: "overview-metrics takings-metrics" }, items.map(([label, key, hint]) =>
    el("section", { class: "overview-metric" }, el("h2", {}, label),
      el("p", { class: "metric-value" }, current[key] === null ? "—" : key === "total" ? money(current[key])
        : key === "success_rate" ? current[key] + "%" : number(current[key])),
      el("p", { class: "metric-comparison" }, previous ? change(current[key], previous[key], key === "success_rate") : hint))));
}

function chart(rows) {
  const key = selection.metric;
  const amount = key === "total";
  const format = amount ? money : number;
  const max = Math.max(0, ...rows.map((row) => row[key]));
  const width = 760, left = 90, right = 744, top = 18, bottom = 200;
  const graphic = svg("svg", { viewBox: `0 0 ${width} 236`, class: "takings-chart-svg",
    role: "img", "aria-label": `${amount ? "Successful amount" : "Successful payments"} by ${selection.group}` });
  const scale = max || 1;
  for (let i = 0; i <= 4; i++) {
    const y = bottom - (bottom - top) * i / 4;
    const value = max * i / 4;
    graphic.append(svg("line", { x1: left, x2: right, y1: y, y2: y, class: "chart-grid" }));
    if (max || i === 0) graphic.append(svg("text", { x: left - 8, y: y + 4, "text-anchor": "end", class: "chart-label" },
      (amount ? "KSh " : "") + new Intl.NumberFormat("en-KE", { notation: "compact", maximumFractionDigits: 1 }).format(value)));
  }
  const step = (right - left) / Math.max(1, rows.length);
  const marks = [];
  const labelEvery = Math.max(1, Math.ceil(rows.length / 5));
  rows.forEach((row, i) => {
    const x = left + step * (i + .5), h = (bottom - top) * row[key] / scale;
    const bar = svg("rect", { x: x - step * .34, y: bottom - h, width: step * .68, height: h,
      rx: Math.min(3, step * .15), class: "chart-bar" });
    const hit = svg("rect", { x: x - step / 2, y: top, width: step, height: bottom - top,
      class: "takings-hit" });
    hit.append(svg("title", {}, `${periodLabel(row.period)}: ${format(row[key])}`));
    graphic.append(bar, hit);
    marks.push({ bar, hit });
    if (i % labelEvery === 0) graphic.append(svg("text", { x, y: 223, "text-anchor": "middle", class: "chart-label" },
      dateLabel(row.period, row.period.length === 7 ? { month: "short", year: "2-digit" } : { day: "numeric", month: "short" })));
  });
  const detail = el("p", { class: "takings-chart-detail", "aria-live": "polite" },
    max ? "Select a bar or use the arrow keys to inspect values." : "No successful payments in this period.");
  let active = -1;
  const inspect = (i) => {
    if (!rows.length) return;
    if (active >= 0) marks[active].bar.classList.remove("is-selected");
    active = Math.max(0, Math.min(i, rows.length - 1));
    marks[active].bar.classList.add("is-selected");
    const row = rows[active];
    detail.textContent = `${periodLabel(row.period)} · ${money(row.total)} · ${number(row.successful)} successful payments`;
  };
  marks.forEach(({ hit }, i) => {
    hit.addEventListener("pointerenter", () => inspect(i));
    hit.addEventListener("click", () => inspect(i));
  });
  const region = el("div", { class: "chart-visual takings-chart", tabindex: "0", role: "region",
    "aria-label": "Takings chart. Use left and right arrow keys to inspect values.",
    onkeydown: (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      inspect(active < 0 ? 0 : active + (event.key === "ArrowRight" ? 1 : -1));
    } }, graphic);
  return el("div", {}, region, detail);
}

function breakdown(rows, totals) {
  const headings = ["Period", "Successful amount", "Successful", "Attempts", "Success rate"];
  const rate = (v) => v === null ? "—" : v + "%";
  const cells = (row) => [money(row.total), number(row.successful), number(row.attempts), rate(row.success_rate)];
  const line = (label, values, tag = "td") => el("tr", {}, el(tag, { scope: tag === "th" ? "row" : undefined }, label),
    values.map((v) => el("td", { class: "num" }, v)));
  return el("section", { class: "overview-panel takings-breakdown" }, el("h2", {}, "Takings breakdown"),
    el("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": "Takings breakdown table" },
      el("table", {}, el("thead", {}, el("tr", {}, headings.map((h, i) =>
        el("th", { scope: "col", class: i ? "num" : "" }, h)))),
      el("tbody", {}, totals.attempts ? rows.map((row) => line(periodLabel(row.period), cells(row), "th"))
        : el("tr", {}, el("td", { colSpan: headings.length, class: "muted" }, "No payment attempts in this period."))),
      el("tfoot", {}, line("Total", cells(totals), "th")))));
}

export async function takings() {
  if (!selection.first || (selection.preset && selection.last !== today())) setPreset(selection.preset || 30);
  const title = el("h1", {}, "Takings");
  const subtitle = el("p", { class: "report-subtitle muted" }, "Review successful amounts and payment performance.");
  const output = el("div", { class: "takings-output" });
  const status = el("p", { class: "report-range muted" });
  const error = el("p", { class: "error", role: "alert" });
  const first = el("input", { type: "date", min: "2000-01-01", max: "2100-01-01" });
  const last = el("input", { type: "date", min: "2000-01-01", max: "2100-01-01" });
  const custom = el("form", { class: "takings-custom", hidden: true }, el("label", {}, "From", first),
    el("label", {}, "To", last), el("button", { type: "submit" }, "Apply"));
  const presets = el("div", { class: "period-selector", role: "group", "aria-label": "Date range" });
  const compare = el("input", { type: "checkbox", checked: selection.compare });
  const filters = el("section", { class: "overview-panel takings-filters", "aria-label": "Report filters" },
    presets, custom, status, el("label", { class: "takings-compare" }, compare, "Compare with previous period"), error);
  let request = 0;
  const updateControls = () => {
    for (const control of presets.children) control.setAttribute("aria-pressed",
      String(control.dataset.days === String(selection.preset || "custom")));
    custom.hidden = Boolean(selection.preset);
    first.value = selection.first;
    last.value = selection.last;
    status.textContent = `${dateLabel(selection.first)} – ${dateLabel(selection.last)} · Nairobi time`;
  };
  const renderReport = (rows, previous) => {
    const current = figures(rows);
    const metric = el("div", { class: "period-selector", role: "group", "aria-label": "Chart metric" });
    const group = el("div", { class: "period-selector", role: "group", "aria-label": "Group by" });
    const plot = el("div");
    const redraw = () => {
      for (const c of metric.children) c.setAttribute("aria-pressed", String(c.dataset.value === selection.metric));
      plot.replaceChildren(chart(rows));
    };
    for (const [value, label] of [["total", "Amount"], ["successful", "Payments"]]) metric.append(el("button", {
      type: "button", class: "period-button", "data-value": value, onclick: () => { selection.metric = value; redraw(); },
    }, label));
    for (const [value, label] of [["day", "Day"], ["month", "Month"]]) group.append(el("button", {
      type: "button", class: "period-button", "data-group": value, "aria-pressed": String(selection.group === value),
      onclick: () => { if (selection.group !== value) { selection.group = value; load(true); } },
    }, label));
    redraw();
    output.replaceChildren(metricCards(current, previous && figures(previous)),
      el("section", { class: "overview-panel" }, el("div", { class: "overview-section-heading takings-chart-heading" },
        el("h2", {}, "Takings activity"), el("div", { class: "takings-controls" }, metric, group)), plot),
      breakdown(rows, current));
  };
  async function load(restoreGroupFocus = false) {
    const mine = ++request;
    error.textContent = "";
    updateControls();
    output.replaceChildren(el("p", { class: "loading-state", role: "status" }, "Loading takings"));
    try {
      const days = length(selection.first, selection.last);
      const previousLast = shift(selection.first, -1);
      const previousFirst = shift(selection.first, -days);
      const comparePossible = selection.compare && previousFirst >= "2000-01-01";
      const [rows, comparison] = await Promise.all([
        api("GET", "/reports/takings?" + query()),
        comparePossible ? api("GET", "/reports/takings?" + query(previousFirst, previousLast))
          .then((rows) => ({ rows }), () => ({ failed: true })) : Promise.resolve(null),
      ]);
      if (mine !== request) return;
      if (selection.compare && !comparePossible) error.textContent = "The previous period is outside the supported date range.";
      if (comparison?.failed) error.textContent = "Couldn’t load the previous period. Refresh to try again.";
      renderReport(rows, comparison?.rows || null);
      if (restoreGroupFocus) output.querySelector(`[data-group="${selection.group}"]`)?.focus();
    } catch (e) {
      if (mine !== request) return;
      output.replaceChildren(el("section", { class: "overview-panel" }, el("p", { role: "alert" }, "Couldn’t load takings. " + e.message),
        button("Retry", load)));
    }
  }
  for (const [days, label] of [[7, "7 days"], [30, "30 days"], [90, "90 days"], [0, "Custom"]]) {
    presets.append(el("button", { type: "button", class: "period-button", "data-days": days || "custom",
      onclick: () => {
        if (!days) {
          selection.preset = 0;
          updateControls();
          first.focus();
          return;
        }
        setPreset(days);
        load();
      } }, label));
  }
  custom.addEventListener("submit", (event) => {
    event.preventDefault();
    const days = length(first.value, last.value);
    if (!first.value || !last.value || !Number.isFinite(days) || days < 1 || days > 366) {
      error.textContent = "Choose a range of 1 to 366 days, with From on or before To.";
      return;
    }
    selection.first = first.value;
    selection.last = last.value;
    selection.group = days > 60 ? "month" : "day";
    load();
  });
  compare.addEventListener("change", () => { selection.compare = compare.checked; load(); });
  const exportCsv = async () => {
    const response = await api("GET", "/reports/takings/export?" + query(), undefined, { raw: true });
    const url = URL.createObjectURL(await response.blob());
    const link = el("a", { href: url, download: "takings.csv" });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const actions = el("div", { class: "page-actions" }, can("transactions.export") && button("Export CSV", exportCsv));
  await load();
  return [title, subtitle, actions, filters, output];
}
