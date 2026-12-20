(() => {
  "use strict";
  const button = document.getElementById("nv-music-share");
  const link = document.getElementById("nv-campaign-link");
  const result = document.getElementById("nv-music-status");
  if (!button || !link || !result) return;
  button.addEventListener("click", async () => {
    if (navigator.share) {
      try { await navigator.share({title:button.dataset.shareTitle || "One Namibia, One Vibe",text:button.dataset.shareText || "Watch NamVibe’s official music video",url:link.value}); result.textContent = "Ready to share."; return; }
      catch (error) { if (error && error.name === "AbortError") return; }
    }
    try { await navigator.clipboard.writeText(link.value); result.textContent = "Link copied. Share it with your friends."; }
    catch (_) { link.focus(); link.select(); result.textContent = "Select and copy the link above."; }
  });
})();
