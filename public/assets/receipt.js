import { api, el, money, when } from "./core.js?v=d3-3";

const view = document.getElementById("receipt-view");
const id = location.pathname.split("/").pop();

async function loadReceipt() {
  try {
    const receipt = await api("GET", "/transactions/" + id + "/receipt");
    const fields = [["Receipt number", receipt.receipt_number], ["Merchant reference", receipt.merchant_reference],
      ["Client", receipt.client], ["Customer phone", receipt.phone], ["Confirmed", when(receipt.confirmed_at)],
      ["Payment ID", receipt.id]];
    const details = el("dl", { class: "payment-detail-facts" });
    for (const [label, value] of fields) {
      if (value === null || value === undefined || value === "") continue;
      details.append(el("div", { class: "payment-detail-row" }, el("dt", {}, label), el("dd", {}, value)));
    }
    view.replaceChildren(
      el("div", { class: "receipt-actions" },
        el("a", { href: "/app#payments/" + id }, "Back to payment"),
        el("button", { type: "button", onclick: () => window.print() }, "Print receipt")),
      el("article", { class: "receipt-paper" }, el("p", { class: "receipt-brand" }, "CrawPay"),
        el("h1", {}, "Payment receipt"), el("p", {}, receipt.organization),
        el("p", { class: "receipt-amount" }, money(receipt.amount)), el("p", {}, "✓ Paid"), details));
  } catch (error) {
    view.replaceChildren(el("h1", {}, "Receipt unavailable"), el("p", { role: "alert" }, error.message),
      el("a", { href: "/app" }, "Open dashboard"));
  }
}

loadReceipt();
