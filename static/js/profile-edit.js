(function () {
  'use strict';

  function csrfToken() {
    var input = document.querySelector('input[name="_csrf_token"]');
    var meta = document.querySelector('meta[name="csrf-token"]');
    return input ? input.value : (meta ? meta.content : '');
  }

  function status(card, message, isError) {
    var el = card.querySelector('.prompt-status');
    if (!el) return;
    el.textContent = message;
    el.className = 'prompt-status' + (isError ? ' is-error' : ' is-success');
  }

  function syncPromptLimit() {
    var button = document.getElementById('addPromptBtn');
    var list = document.getElementById('promptsList');
    if (!button || !list) return;
    button.disabled = list.querySelectorAll('.prompt-edit-card').length >= 8;
    button.textContent = button.disabled ? 'Prompt limit reached' : '+ Add prompt';
  }

  function setBusy(card, busy) {
    card.dataset.busy = busy ? 'true' : '';
    card.querySelectorAll('button').forEach(function (button) { button.disabled = busy; });
    card.setAttribute('aria-busy', String(busy));
  }

  function jsonResponse(response) {
    return response.json().then(function (data) {
      if (!response.ok || !data.ok) throw new Error(data.error || 'Unable to save. Please try again.');
      return data;
    });
  }

  function savePrompt(card) {
    if (card.dataset.busy) return;
    var question = card.querySelector('[data-field="prompt_text"]');
    var answer = card.querySelector('[data-field="answer"]');
    if (!question.value.trim() || !answer.value.trim()) {
      status(card, 'Enter a question and an answer.', true);
      (!question.value.trim() ? question : answer).focus();
      return;
    }
    var body = new URLSearchParams();
    body.set('prompt_text', question.value.trim());
    body.set('answer', answer.value.trim());
    var id = card.getAttribute('data-prompt-id');
    if (id) body.set('prompt_id', id);
    setBusy(card, true);
    status(card, 'Saving…', false);
    fetch('/profile/api/prompt', {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfToken(), 'Accept': 'application/json' },
      body: body
    }).then(jsonResponse).then(function (data) {
      if (!data.prompt_id) throw new Error('Saved, but unable to refresh this prompt. Reload before editing again.');
      card.setAttribute('data-prompt-id', data.prompt_id);
      card.querySelectorAll('button').forEach(function (button) {
        button.setAttribute('data-prompt-id', data.prompt_id);
      });
      card.classList.remove('is-new');
      status(card, 'Saved.', false);
    }).catch(function (error) {
      status(card, error.message || 'Save failed. Check your connection.', true);
    }).finally(function () { setBusy(card, false); });
  }

  function removeCard(card) {
    var list = document.getElementById('promptsList');
    card.remove();
    if (list && !list.querySelector('.prompt-edit-card')) {
      var empty = document.createElement('p');
      empty.className = 'prompt-empty';
      empty.textContent = 'No prompts yet. Add one to help people start a conversation.';
      list.appendChild(empty);
    }
    syncPromptLimit();
    var add = document.getElementById('addPromptBtn');
    if (add && !add.disabled) add.focus();
  }

  function removePrompt(card) {
    if (card.dataset.busy) return;
    var id = card.getAttribute('data-prompt-id');
    if (!id) { removeCard(card); return; }
    setBusy(card, true);
    status(card, 'Removing…', false);
    fetch('/profile/api/prompt/' + encodeURIComponent(id), {
      method: 'DELETE',
      headers: { 'X-CSRF-Token': csrfToken(), 'Accept': 'application/json' }
    }).then(jsonResponse).then(function () {
      removeCard(card);
    }).catch(function (error) {
      setBusy(card, false);
      status(card, error.message || 'Remove failed. Check your connection.', true);
    });
  }

  function wireCard(card) {
    var save = card.querySelector('.prompt-save-btn');
    var remove = card.querySelector('.prompt-delete-btn');
    if (save) save.addEventListener('click', function () { savePrompt(card); });
    if (remove) remove.addEventListener('click', function () { removePrompt(card); });
  }

  function reveal(field) {
    if (!field) return;
    var ancestor = field.parentElement;
    while (ancestor) {
      if (ancestor.tagName === 'DETAILS') ancestor.open = true;
      ancestor = ancestor.parentElement;
    }
  }

  function revealAnchor() {
    var id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (error) { return; }
    if (!id || id === 'setup-menu') return;
    var field = document.getElementById(id);
    if (!field) return;
    reveal(field);
    field.focus({ preventScroll: true });
    field.scrollIntoView({ block: 'center', behavior: 'auto' });
  }

  function init() {
    var bio = document.getElementById('bio');
    var count = document.getElementById('bioCount');
    if (bio && count) bio.addEventListener('input', function () { count.textContent = bio.value.length; });

    document.querySelectorAll('.interest-option input').forEach(function (input) {
      input.addEventListener('change', function () {
        input.closest('.interest-option').classList.toggle('selected', input.checked);
      });
    });
    document.querySelectorAll('.prompt-edit-card').forEach(wireCard);

    var add = document.getElementById('addPromptBtn');
    var sequence = 0;
    if (add) add.addEventListener('click', function () {
      var list = document.getElementById('promptsList');
      if (!list || add.disabled) return;
      var empty = list.querySelector('.prompt-empty');
      if (empty) empty.remove();
      sequence += 1;
      var key = 'newPrompt' + sequence;
      var card = document.createElement('div');
      card.className = 'prompt-edit-card is-new';
      card.innerHTML =
        '<div class="form-group"><label for="' + key + 'Question">Prompt question</label>' +
        '<input type="text" id="' + key + 'Question" class="form-input" data-field="prompt_text" maxlength="200" placeholder="A question people can ask you"></div>' +
        '<div class="form-group"><label for="' + key + 'Answer">Your answer</label>' +
        '<textarea id="' + key + 'Answer" class="form-textarea" data-field="answer" rows="2" maxlength="500" placeholder="Your answer"></textarea></div>' +
        '<div class="prompt-edit-card__actions">' +
        '<button type="button" class="btn btn-ghost btn-sm prompt-save-btn">Save</button>' +
        '<button type="button" class="btn btn-ghost btn-sm prompt-delete-btn">Remove</button>' +
        '<span class="prompt-status" aria-live="polite"></span></div>';
      list.appendChild(card);
      wireCard(card);
      syncPromptLimit();
      card.querySelector('input').focus();
    });
    syncPromptLimit();
    document.addEventListener('invalid', function (event) { reveal(event.target); }, true);
    window.addEventListener('hashchange', revealAnchor);
    revealAnchor();
    var errors = document.getElementById('profileFormErrors');
    if (errors) errors.focus();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
