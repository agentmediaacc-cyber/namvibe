/* NamVibe Phase 12 — WhatsApp verification pages.
   The "I've sent the message" button is a local UI-only flag: it flips a
   sessionStorage marker and starts polling. The server never receives it and
   it can never mark verification passed — only a signed provider callback
   can. The one-time code exists only in the instruction page's DOM and is
   never persisted or sent anywhere. */
(function () {
  "use strict";

  var instructionCode = window.__NAM_VERIFY_CODE__ || null;

  function csrfToken() {
    var el = document.querySelector('meta[name="csrf-token"]');
    return el ? el.getAttribute("content") : "";
  }

  function qs(id) {
    return document.getElementById(id);
  }

  function status(el, message, kind) {
    if (!el) return;
    el.textContent = message;
    el.classList.remove("is-error", "is-ok");
    if (kind) el.classList.add("is-" + kind);
  }

  var copyBtn = qs("btn-copy-code");
  var messageChip = qs("wa-message-chip");

  if (copyBtn && messageChip) {
    copyBtn.addEventListener("click", function () {
      var text = messageChip.textContent.trim();
      function done() {
        copyBtn.textContent = "Copied";
        setTimeout(function () { copyBtn.textContent = "Copy message"; }, 2000);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, done);
      } else {
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand("copy"); } catch (e) {}
        document.body.removeChild(ta);
        done();
      }
    });
  }

  /* Countdown from the issued code's expiry (instruction page). */
  var countdownEl = qs("wa-countdown");
  var expiresISO = window.__NAM_VERIFY_EXPIRES_ISO__ || null;
  var countdownTimer = null;

  function startCountdown() {
    if (!countdownEl || !expiresISO) return;
    var end = new Date(expiresISO).getTime();
    if (isNaN(end)) return;
    function tick() {
      var ms = end - Date.now();
      if (ms <= 0) {
        countdownEl.textContent = "now expired";
        countdownEl.closest("li").style.color = "#b71c1c";
        clearInterval(countdownTimer);
        return;
      }
      var total = Math.floor(ms / 1000);
      var mins = Math.floor(total / 60);
      var secs = total % 60;
      countdownEl.textContent = mins + ":" + (secs < 10 ? "0" : "") + secs;
    }
    tick();
    countdownTimer = setInterval(tick, 1000);
  }
  startCountdown();

  var sentBtn = qs("btn-sent-message");
  var waitingPanel = qs("waiting-panel");
  var statusEl = qs("wa-status");
  var pollingTimer = null;
  var alreadyPolling = false;

  function startPolling() {
    if (alreadyPolling) return;
    alreadyPolling = true;
    pollingTimer = setInterval(function () {
      fetch("/auth/register/whatsapp/status", { credentials: "same-origin" })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (!data.ok) return;
          if (data.passed) {
            clearInterval(pollingTimer);
            pollingTimer = null;
            window.location.href = "/auth/register/review";
            return;
          }
          if (statusEl) {
            var label = "Waiting for your message…";
            if (data.state === "expired") label = "That code has expired. Request a new one below.";
            else if (data.state === "failed") label = "Verification failed. Request a new code below.";
            status(statusEl, label, "");
          }
        })
        .catch(function () {});
    }, 5000);
  }

  if (sentBtn) {
    sentBtn.addEventListener("click", function () {
      try { sessionStorage.setItem("namvibe_wa_sent", "1"); } catch (e) {}
      sentBtn.disabled = true;
      sentBtn.textContent = "Message sent ✓";
      if (waitingPanel) waitingPanel.style.display = "";
      if (statusEl) statusEl.textContent = "We're checking now. This page updates automatically.";
      if (instructionCode) {
        var codeEl = qs("verification-code");
        if (codeEl) codeEl.setAttribute("aria-hidden", "true");
      }
      startPolling();
    });
  }

  /* If the user already confirmed "sent" (or returns to the waiting page),
     start polling immediately so a refresh never loses the wait state. */
  var alreadySent = false;
  try { alreadySent = sessionStorage.getItem("namvibe_wa_sent") === "1"; } catch (e) {}
  if (alreadySent) {
    if (sentBtn) { sentBtn.disabled = true; sentBtn.textContent = "Message sent ✓"; }
    if (waitingPanel) waitingPanel.style.display = "";
    if (statusEl) statusEl.textContent = "We're checking now. This page updates automatically.";
    if (instructionCode) {
      var cEl = qs("verification-code");
      if (cEl) cEl.setAttribute("aria-hidden", "true");
    }
    startPolling();
  }
})();