(() => {
  const url = document.getElementById('app-share-url');
  const status = document.getElementById('share-result');
  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) throw Error();
      await navigator.clipboard.writeText(url.value);
      status.textContent = 'Download link copied.';
    } catch {
      url.focus();
      url.select();
      status.textContent = 'Select and copy the download link above.';
    }
  };
  document.getElementById('copy-app-link').addEventListener('click', copy);
  document.getElementById('share-app').addEventListener('click', async () => {
    if (!navigator.share) return copy();
    try {
      await navigator.share({title: 'NamVibe for Android', text: 'Join me on NamVibe! Download the official Android app.', url: url.value});
      status.textContent = 'Download page shared.';
    } catch (error) {
      if (error.name !== 'AbortError') await copy();
    }
  });
})();
