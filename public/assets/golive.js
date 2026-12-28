"use strict";
(function () {
  const form = document.getElementById("form");
  const status = document.getElementById("status");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    const body = Object.fromEntries(new FormData(form));
    if (!body.contact_phone) delete body.contact_phone;
    try {
      const response = await fetch("/api/v1/live-requests", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const result = await response.json();
      status.textContent = result.message;
      if (response.ok) { form.hidden = true; return; }
    } catch (error) {
      status.textContent = "Something went wrong. Try again.";
    }
    button.disabled = false;
  });
})();
