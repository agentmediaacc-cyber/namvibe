(() => {
  "use strict";
  if (window.NamVibeCampaignStories) return;
  window.NamVibeCampaignStories = true;
  const dialog = document.querySelector("[data-nv-campaign-viewer]");
  const video = dialog?.querySelector("video");
  let active = null;
  let returnFocus = null;
  const q = selector => dialog?.querySelector(selector);
  const stories = () => Array.from(document.querySelectorAll("[data-nv-story-open]"));
  const setStatus = (node, message) => {
    if (!node) return;
    node.textContent = message;
    node.hidden = !message;
  };
  function track(anchor) {
    // Preserve the existing first-party campaign click counter without following
    // its redirect when the visitor chooses the in-page player.
    if (!anchor.dataset.storyTrack) return;
    fetch(anchor.dataset.storyTrack, {credentials:"same-origin",redirect:"manual",keepalive:true}).catch(() => {});
  }
  function updateProgress() {
    if (!video) return;
    const percent = Number.isFinite(video.duration) && video.duration > 0 ? Math.min(100,video.currentTime/video.duration*100) : 0;
    const bar = q("[data-nv-story-progress]");
    bar.setAttribute("aria-valuenow", String(Math.round(percent)));
    bar.firstElementChild.style.width = percent + "%";
  }
  function openStory(anchor, opener) {
    if (!dialog || !video || typeof dialog.showModal !== "function") return false;
    const data = anchor.dataset;
    video.pause();
    video.removeAttribute("src");
    video.load();
    active = anchor;
    dialog.dataset.storyTheme = data.storyTheme;
    q("[data-nv-story-title]").textContent = data.storyTitle;
    q("[data-nv-story-caption]").textContent = data.storyCaption;
    q("[data-nv-story-lyrics]").hidden = data.storyLyrics !== "true";
    q("[data-nv-story-page]").href = data.storyPage;
    q("[data-nv-story-download]").href = data.storyDownload;
    const share = q("[data-nv-story-share]");
    share.dataset.sharePage = data.storyPage;
    share.dataset.shareTitle = data.storyTitle;
    setStatus(q("[data-nv-share-status]"), "");
    setStatus(q("[data-nv-story-error]"), "");
    video.poster = data.storyCover;
    video.src = data.storyVideo;
    video.setAttribute("aria-label",data.storyTitle);
    const list = stories(), index = list.indexOf(anchor);
    q("[data-nv-story-step='-1']").hidden = index < 1;
    q("[data-nv-story-step='1']").hidden = index < 0 || index >= list.length - 1;
    updateProgress();
    if (!dialog.open) {
      returnFocus = opener || anchor;
      dialog.showModal();
      document.documentElement.classList.add("nv-campaign-viewing");
    }
    track(anchor);
    video.play().catch(() => {
      if (active === anchor) setStatus(q("[data-nv-story-error]"), "Press play to start the video.");
    });
    return true;
  }
  async function shareStory(button) {
    const url = new URL(button.dataset.sharePage, location.origin).href;
    const title = button.dataset.shareTitle || "NamVibe";
    const status = button.closest("[data-nv-campaign-story], [data-nv-campaign-viewer]")?.querySelector("[data-nv-share-status]");
    if (navigator.share) {
      try { await navigator.share({title, text:"Watch this official NamVibe video", url}); return; }
      catch (error) { if (error?.name === "AbortError") return; }
    }
    try {
      await navigator.clipboard.writeText(url);
      setStatus(status, "Link copied. Ready to share!");
    } catch (_) {
      if (status) {
        status.replaceChildren(document.createTextNode("Copy this link: "));
        const link = document.createElement("a");
        link.href = url; link.textContent = url; status.append(link); status.hidden = false;
      }
    }
  }
  document.addEventListener("click", event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const target = event.target.closest?.("[data-nv-story-open], [data-nv-story-watch], [data-nv-story-share], [data-nv-story-close], [data-nv-story-step]");
    if (!target) return;
    if (target.hasAttribute("data-nv-story-share")) { event.preventDefault(); shareStory(target); return; }
    if (target.hasAttribute("data-nv-story-close")) { closeStory(); return; }
    if (target.hasAttribute("data-nv-story-step")) {
      const list = stories(), next = list[list.indexOf(active) + Number(target.dataset.nvStoryStep)];
      if (next) openStory(next, returnFocus);
      return;
    }
    const anchor = target.hasAttribute("data-nv-story-open") ? target : target.closest("[data-nv-campaign-story]")?.querySelector("[data-nv-story-open]");
    if (anchor && openStory(anchor, target)) event.preventDefault();
  });
  if (!dialog || !video) return;
  function releaseStory() {
    if (dialog.open || (!active && !returnFocus)) return;
    active = null;
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("poster");
    video.load();
    document.documentElement.classList.remove("nv-campaign-viewing");
    returnFocus?.focus({preventScroll:true});
    returnFocus = null;
  }
  function closeStory() {
    if (dialog?.open) dialog.close();
    releaseStory();
  }
  dialog.addEventListener("close", releaseStory);
  dialog.addEventListener("cancel", event => { event.preventDefault(); closeStory(); });
  dialog.addEventListener("click", event => { if (event.target === dialog) closeStory(); });
  video.addEventListener("timeupdate",updateProgress);
  video.addEventListener("loadedmetadata",updateProgress);
  video.addEventListener("playing",()=>setStatus(q("[data-nv-story-error]"),""));
  video.addEventListener("error",()=>{if(active)setStatus(q("[data-nv-story-error]"),"Unable to stream. Try the download or full video page.");});
  document.addEventListener("visibilitychange",()=>{if(document.hidden && dialog.open) video.pause();});
})();
