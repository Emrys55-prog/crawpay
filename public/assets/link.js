"use strict";
// The token is after "#", so it never reaches the server in a URL. It is removed from the address bar at once.
(function () {
  const params = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  const $ = (id) => document.getElementById(id);
  const setup = params.get("setup");
  const recovery = params.get("recovery");
  if (!setup && !recovery) {
    $("status").textContent = "Open the link from your email again.";
    return;
  }
  $("title").textContent = setup ? "Set your password" : "Confirm account recovery";
  $("field").hidden = !setup;
  $("go").hidden = false;
  $("go").textContent = setup ? "Set password" : "Confirm request";
  $("go").addEventListener("click", async () => {
    $("go").disabled = true;
    const path = setup ? "/api/v1/auth/setup-password" : "/api/v1/auth/recovery-confirm";
    const body = setup ? { token: setup, password: $("password").value } : { token: recovery };
    try {
      const response = await fetch(path, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const result = await response.json();
      if (response.ok) {
        $("field").hidden = true;
        $("go").hidden = true;
        $("status").textContent = setup ? "Password set. You can now sign in." : "Request confirmed.";
        return;
      }
      $("status").textContent = result.message;
    } catch (error) {
      $("status").textContent = "Something went wrong. Try again.";
    }
    $("go").disabled = false;
  });
})();
