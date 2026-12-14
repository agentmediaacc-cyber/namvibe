/* NamVibe registration wizard client logic (Phase 12).
   Server validation remains authoritative; this file only enhances UX.
   The verification hub is now handled by verify_whatsapp.js and
   verify_camera.js; OTP/email flows no longer exist. */
(function () {
  "use strict";

  var confirmEl = document.getElementById("confirm_password");
  var passwordEl = document.getElementById("password");
  var message = document.getElementById("confirm-password-error");
  if (confirmEl && passwordEl && message) {
    confirmEl.form.addEventListener("submit", function (ev) {
      if (passwordEl.value !== confirmEl.value) {
        ev.preventDefault();
        message.hidden = false;
        message.textContent = "Passwords do not match.";
        confirmEl.setAttribute("aria-invalid", "true");
        confirmEl.focus();
      }
    });
    function clearMismatch() {
      message.hidden = true;
      message.textContent = "";
      confirmEl.removeAttribute("aria-invalid");
    }
    confirmEl.addEventListener("input", clearMismatch);
    passwordEl.addEventListener("input", clearMismatch);
  }

  document.querySelectorAll("[data-password-toggle]").forEach(function (button) {
    button.addEventListener("click", function () {
      var field = document.getElementById(button.getAttribute("data-password-toggle"));
      if (!field) return;
      var visible = field.type === "text";
      field.type = visible ? "password" : "text";
      button.textContent = visible ? "Show password" : "Hide password";
      button.setAttribute("aria-pressed", visible ? "false" : "true");
    });
  });

  /* Make the existing server-backed choices feel like an app without
     replacing their native, keyboard-accessible inputs. */
  document.querySelectorAll(".choice-card").forEach(function (card) {
    var input = card.querySelector("input");
    if (!input) return;
    function sync() { card.classList.toggle("is-selected", input.checked); }
    input.addEventListener("change", sync);
    sync();
  });

  document.querySelectorAll(".auth-form").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      if (ev.defaultPrevented) return;
      var button = form.querySelector("button[type='submit']");
      if (button && !button.disabled) {
        button.disabled = true;
        button.classList.add("is-loading");
        button.setAttribute("aria-busy", "true");
      }
    });
  });
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    document.querySelectorAll(".auth-form button.is-loading[aria-busy]").forEach(function (button) {
      button.disabled = false;
      button.classList.remove("is-loading");
      button.removeAttribute("aria-busy");
    });
  });
})();
