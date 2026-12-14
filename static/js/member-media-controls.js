(() => {
  const selector = 'img,video,audio';
  function protect(media) {
    media.draggable = false;
    if (media.matches('video,audio')) {
      const tokens = new Set((media.getAttribute('controlslist') || '').split(/\s+/).filter(Boolean));
      tokens.add('nodownload');
      media.setAttribute('controlslist', [...tokens].join(' '));
    }
    media.style.webkitTouchCallout = 'none';
  }
  function scan(root) {
    if (root.matches?.(selector)) protect(root);
    root.querySelectorAll?.(selector).forEach(protect);
  }
  scan(document);
  new MutationObserver(records => {
    for (const record of records) record.addedNodes.forEach(scan);
  }).observe(document.body, {subtree:true, childList:true});
  for (const type of ['contextmenu', 'dragstart']) {
    document.addEventListener(type, event => {
      if (event.target.closest?.(selector)) event.preventDefault();
    });
  }
})();
