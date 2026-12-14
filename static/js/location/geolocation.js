(function () {
  "use strict";

  var locationState = {
    supported: "geolocation" in navigator,
    permission: "unknown",
    watching: false,
  };

  function getCSRFToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) return meta.getAttribute("content");
    var input = document.querySelector('input[name="_csrf_token"]');
    if (input) return input.value;
    return "";
  }

  function getBaseUrl() {
    var u = document.querySelector('meta[name="profile-base-url"]');
    return u ? u.getAttribute("content") : "/profile";
  }

  function statusMessage(msg, type) {
    var el = document.getElementById("location-status");
    if (!el) return;
    el.textContent = msg;
    el.className = "location-status " + (type || "info");
  }

  function updateUI(data) {
    var cityEl = document.getElementById("location-city");
    var visEl = document.getElementById("location-visibility");
    var updatedEl = document.getElementById("location-updated");
    var sourceEl = document.getElementById("location-source");
    var removeBtn = document.getElementById("location-remove-btn");
    var updateBtn = document.getElementById("location-update-btn");

    if (data && data.has_location) {
      if (cityEl) cityEl.textContent = data.city || data.region || data.country || "Unknown";
      if (visEl) visEl.textContent = data.visibility || "city";
      if (updatedEl) {
        var d = new Date(data.last_updated);
        updatedEl.textContent = d.toLocaleString();
      }
      if (sourceEl) sourceEl.textContent = data.source || "unknown";
      if (removeBtn) removeBtn.style.display = "";
      if (updateBtn) updateBtn.textContent = "Update Location";
    } else {
      if (cityEl) cityEl.textContent = "Not set";
      if (updatedEl) updatedEl.textContent = "Never";
      if (sourceEl) sourceEl.textContent = "-";
      if (visEl) visEl.textContent = "-";
      if (removeBtn) removeBtn.style.display = "none";
      if (updateBtn) updateBtn.textContent = "Set Location";
    }
  }

  function setVisibility(val) {
    if (!val) return;
    var csrf = getCSRFToken();
    var base = getBaseUrl();
    statusMessage("Saving visibility...", "info");
    fetch(base + "/api/location/visibility", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify({ visibility: val }),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.ok) {
          statusMessage("Visibility updated.", "success");
          var visEl = document.getElementById("location-visibility");
          if (visEl) visEl.textContent = val;
        } else {
          statusMessage("Failed to update visibility.", "error");
        }
      })
      .catch(function () {
        statusMessage("Network error updating visibility.", "error");
      });
  }

  function sendLocation(pos) {
    var csrf = getCSRFToken();
    var base = getBaseUrl();
    var coords = pos.coords;
    statusMessage("Saving location...", "info");

    var payload = {
      latitude: coords.latitude,
      longitude: coords.longitude,
      accuracy: coords.accuracy || null,
      source: coords.accuracy < 30 ? "gps" : coords.accuracy < 500 ? "wifi" : "network",
      visibility: document.getElementById("location-visibility-select")
        ? document.getElementById("location-visibility-select").value
        : "city",
    };

    fetch(base + "/api/location/update", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify(payload),
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.ok) {
          statusMessage("Location updated successfully.", "success");
          refreshLocation();
        } else {
          statusMessage(data.error || "Failed to save location.", "error");
        }
      })
      .catch(function () {
        statusMessage("Network error saving location.", "error");
      });
  }

  function handleError(err) {
    var msg = "";
    switch (err.code) {
      case err.PERMISSION_DENIED:
        msg = "Location access denied. Enable in browser settings.";
        break;
      case err.POSITION_UNAVAILABLE:
        msg = "Location unavailable. Try again.";
        break;
      case err.TIMEOUT:
        msg = "Location request timed out. Try again.";
        break;
      default:
        msg = "Unknown geolocation error.";
    }
    statusMessage(msg, "error");
  }

  function requestLocation() {
    if (!locationState.supported) {
      statusMessage("Geolocation not supported by your browser.", "error");
      return;
    }
    statusMessage("Requesting location...", "info");
    navigator.geolocation.getCurrentPosition(sendLocation, handleError, {
      enableHighAccuracy: true,
      timeout: 10000,
      maximumAge: 300000,
    });
  }

  function refreshLocation() {
    var base = getBaseUrl();
    fetch(base + "/api/location/current", {
      headers: { "X-CSRF-Token": getCSRFToken() },
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        updateUI(data);
      })
      .catch(function () {
        statusMessage("Failed to load location.", "error");
      });
  }

  function removeLocation() {
    if (!confirm("Remove your location data?")) return;
    var csrf = getCSRFToken();
    var base = getBaseUrl();
    statusMessage("Removing location...", "info");
    fetch(base + "/api/location/remove", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrf,
      },
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.ok) {
          statusMessage("Location removed.", "success");
          refreshLocation();
        } else {
          statusMessage("Failed to remove location.", "error");
        }
      })
      .catch(function () {
        statusMessage("Network error.", "error");
      });
  }

  function init() {
    if (locationState.supported) {
      navigator.permissions.query({ name: "geolocation" }).then(function (result) {
        locationState.permission = result.state;
      }).catch(function () {});
    }

    var updateBtn = document.getElementById("location-update-btn");
    if (updateBtn) updateBtn.addEventListener("click", requestLocation);

    var removeBtn = document.getElementById("location-remove-btn");
    if (removeBtn) removeBtn.addEventListener("click", removeLocation);

    var visSelect = document.getElementById("location-visibility-select");
    if (visSelect) visSelect.addEventListener("change", function () {
      setVisibility(this.value);
    });

    refreshLocation();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
