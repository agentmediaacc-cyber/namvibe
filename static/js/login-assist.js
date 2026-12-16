(() => {
  const field = document.getElementById('password');
  const show = document.getElementById('show-password');
  const warning = document.getElementById('caps-warning');
  function setVisible(visible) {
    field.type = visible ? 'text' : 'password';
    show.textContent = visible ? 'Hide' : 'Show';
    show.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
  }
  show.hidden = false;
  show.addEventListener('click', () => setVisible(field.type === 'password'));
  for (const type of ['keydown','keyup']) field.addEventListener(type, e => {
    warning.hidden = !e.getModifierState('CapsLock');
  });
  field.addEventListener('blur', () => warning.hidden = true);
  field.form.addEventListener('submit', () => setVisible(false));
  document.addEventListener('visibilitychange', () => {if (document.hidden) setVisible(false);});
})();
